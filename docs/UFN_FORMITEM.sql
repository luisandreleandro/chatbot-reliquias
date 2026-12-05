USE BDCHK_FORMUFACIL
GO

DROP FUNCTION IF EXISTS dbo.UFN_FORMITEM
GO

CREATE FUNCTION dbo.UFN_FORMITEM(
	@pCodForm INT, @pUsername VARCHAR(60)
)
RETURNS @VRESULT TABLE (
	CodItem INT,
	Correlativo VARCHAR(30),
	Formulario VARCHAR(180),
	FechaRegistro DATETIME,
	UsuarioCreador VARCHAR(90),
	UsuarioActualizador VARCHAR(90),
	Estado VARCHAR(60),
	Comentarios VARCHAR(400),
	Anulado varchar(2),
	Finalizado VARCHAR(2),
	CodArea INT,
	CodEmpresa INT
)
AS
BEGIN
	DECLARE @vCodEmpresa INT, @vCodArea INT, @vTipoUsuario VARCHAR(10)
	DECLARE @vItemsWfl TABLE(eCodItem INT)

	IF NOT EXISTS(SELECT cUsername FROM dbo.USUARIOFORMULARIO WHERE eCodForm=@pCodForm AND cUsername=@pUsername AND cUsaChatbot='1')
		RETURN

	SELECT @vCodEmpresa=eCodEmpresa, @vCodArea=eCodArea, @vTipoUsuario=cCodTipo
	FROM dbo.USUARIO WHERE cUsername=@pUsername

	IF @vTipoUsuario IN ('C', 'A', 'Q', 'CON', 'COM', 'ADM')
	BEGIN
		INSERT INTO @vItemsWfl
		SELECT DISTINCT A.eCodItem FROM dbo.FORMITEMCAMPO A
		INNER JOIN dbo.FORMITEM I ON A.eCodItem=I.eCodItem
		INNER JOIN dbo.FORMCAMPO B ON A.eCodCampo=B.eCodCampo
		INNER JOIN dbo.WFLDESTADO C ON B.eCodForm=C.eCodForm
		INNER JOIN dbo.WFLUSUARIO D ON C.eCodEstado=D.eCodEstado AND A.cValor=D.cUsername
		INNER JOIN dbo.WFLUSUARIO E ON D.eCodEstado=E.eCodEstado AND D.cGrupo=E.cGrupo
		WHERE I.cAnulado='0' AND B.cUsuarioWfl='1'
		AND E.cUsername=@pUsername AND D.cGrupo=CAST(@vCodArea AS VARCHAR(20))
	END

	INSERT INTO @VRESULT
	SELECT A.eCodItem as CodItem, A.cCorrelativo as Correlativo, B.cNombre as Formulario,
		A.fFechaReg as FechaRegistro, A.cUsername as UsuarioCreador, ISNULL(A.cUserMod, '') as UsuarioActualizador,
		A.cCodEstado as Estado, A.cComentarios as Comentarios, IIF(A.cAnulado='1', 'SI', 'NO') as Anulado,
		IIF(A.cFinalizado='1', 'SI', 'NO') as Finalizado, A.eCodArea as CodArea, B.eCodEmpresa as CodEmpresa
	FROM dbo.FORMITEM A
	INNER JOIN dbo.FORMULARIO B ON A.eCodForm=B.eCodForm
	LEFT JOIN dbo.USUARIO C ON A.cUsername=C.cUsername
	LEFT JOIN dbo.USUARIOFORMULARIO D ON B.eCodForm=D.eCodForm AND D.cUsername=@pUsername
	WHERE A.eCodForm=@pCodForm AND B.cActivo='1' AND B.eCodFormPadre IS NULL
	AND (ISNULL(C.eCodArea,0)=IIF(@vTipoUsuario IN ('C','COM'), IIF(D.cEsAdmin='1',ISNULL(C.eCodArea,0),@vCodArea), ISNULL(C.eCodArea,0)))
	AND A.cUsername=IIF(D.cEsAdmin='1' OR @vTipoUsuario IN ('T','Q', 'CON','TIC', 'SUP'), A.cUsername, @pUsername)
	UNION
	SELECT A.eCodItem as CodItem, A.cCorrelativo as Correlativo, B.cNombre as Formulario,
		A.fFechaReg as FechaRegistro, A.cUsername as UsuarioCreador, ISNULL(A.cUserMod, '') as UsuarioActualizador,
		A.cCodEstado as Estado, A.cComentarios as Comentarios, IIF(A.cAnulado='1', 'SI', 'NO') as Anulado,
		IIF(A.cFinalizado='1', 'SI', 'NO') as Finalizado, A.eCodArea as CodArea, B.eCodEmpresa as CodEmpresa
	FROM dbo.FORMITEM A
	INNER JOIN dbo.FORMULARIO B ON A.eCodForm=B.eCodForm
	LEFT JOIN dbo.USUARIO C ON A.cUsername=C.cUsername
	LEFT JOIN dbo.USUARIOFORMULARIO D ON B.eCodForm=D.eCodForm AND D.cUsername=@pUsername
	WHERE A.eCodForm=@pCodForm AND B.cActivo='1' AND B.eCodFormPadre IS NULL
	AND A.eCodItem IN (SELECT eCodItem FROM @vItemsWfl)
	
	RETURN
END
GO

SELECT * FROM dbo.UFN_FORMITEM(1092, 'RUBEN.ROJO@MACONED.COM') WHERE Estado='ENVIADO'
GO